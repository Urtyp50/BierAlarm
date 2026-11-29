// Current position of the iPhone for the radius, called from Python via pyobjus:
//   autoclass('BALocation').start()      asks for permission (once) and looks for a position
//   autoclass('BALocation').hasFix()     1 as soon as a position is known
//   autoclass('BALocation').latitude() / .longitude()
//   autoclass('BALocation').denied()     1 if location access was refused
// Appended to the generated main.m by ios/build.sh.
#import <CoreLocation/CoreLocation.h>

@interface BALocation : NSObject <CLLocationManagerDelegate>
+ (void)start;
+ (int)hasFix;
+ (int)denied;
+ (double)latitude;
+ (double)longitude;
@end

@implementation BALocation
static CLLocationManager *manager = nil;
static BALocation *delegate = nil;
static double lastLat = 0, lastLon = 0;
static int fix = 0;

+ (void)start {
    if (!manager) {
        manager = [CLLocationManager new];
        delegate = [BALocation new];
        manager.delegate = delegate;
        manager.desiredAccuracy = kCLLocationAccuracyHundredMeters;  // the radius needs no exact position
    }
    CLAuthorizationStatus status = manager.authorizationStatus;
    if (status == kCLAuthorizationStatusNotDetermined) {
        [manager requestWhenInUseAuthorization];
    } else if (status == kCLAuthorizationStatusAuthorizedWhenInUse || status == kCLAuthorizationStatusAuthorizedAlways) {
        [manager startUpdatingLocation];
    }
}

+ (int)hasFix { return fix; }
+ (double)latitude { return lastLat; }
+ (double)longitude { return lastLon; }

+ (int)denied {
    if (!manager) return 0;
    CLAuthorizationStatus status = manager.authorizationStatus;
    return status == kCLAuthorizationStatusDenied || status == kCLAuthorizationStatusRestricted;
}

- (void)locationManagerDidChangeAuthorization:(CLLocationManager *)m {
    CLAuthorizationStatus status = m.authorizationStatus;
    if (status == kCLAuthorizationStatusAuthorizedWhenInUse || status == kCLAuthorizationStatusAuthorizedAlways) {
        [m startUpdatingLocation];
    }
}

- (void)locationManager:(CLLocationManager *)m didUpdateLocations:(NSArray<CLLocation *> *)locations {
    CLLocation *loc = locations.lastObject;
    if (!loc) return;
    lastLat = loc.coordinate.latitude;
    lastLon = loc.coordinate.longitude;
    fix = 1;
    [m stopUpdatingLocation];  // one position per app start is enough
}

- (void)locationManager:(CLLocationManager *)m didFailWithError:(NSError *)error {
}
@end
